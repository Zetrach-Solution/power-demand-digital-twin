-- What pub.station_series and pub.station_mean serve for the run being built is the stage's, no more and no less (#1613): the symmetric difference over
-- the station, the md5 of its three runs (net, gross, pv, as the retired loader compared them inside the database) and both means, one row per
-- differing station. The means compare as the real the column holds.
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}

with served as (
    select coalesce(s.station_key, m.station_key) as station_key, md5(s.net || s.gross || s.pv) as series_md5,
           cast(m.mean_net_mw as float) as mean_net_mw, cast(m.mean_pv_mw as float) as mean_pv_mw
    from (select * from {{ ref('pub_station_series') }} where run_id = '{{ run_id }}') as s
    full join (select * from {{ ref('pub_station_mean') }} where run_id = '{{ run_id }}') as m on m.station_key = s.station_key
),

staged as (
    select station_key, md5(net || gross || pv) as series_md5, cast(mean_net_mw as float) as mean_net_mw, cast(mean_pv_mw as float) as mean_pv_mw
    from {{ ref('stg_pub__station_series') }}
)

select 'station_series: served, not staged' as problem, station_key from (select * from served except select * from staged)
union all
select 'station_series: staged, not served', station_key from (select * from staged except select * from served)
