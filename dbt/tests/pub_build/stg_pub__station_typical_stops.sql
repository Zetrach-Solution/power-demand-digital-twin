-- The stops of the typical days (#1569): each station of the run's series has exactly 24 rows in the stage, each calendar month and day type once, and
-- no other station has a row, neither in the stage nor in the run's pub.station_typical. The merge deletes nothing (pub_build_w holds no DELETE on
-- pub.station_typical), so a stray row would stay, served; the remedy is the run's rollback by the Operator (load_build_record.py --rollback removes
-- the run's typical days with its series), then the record loaded again and steps 4 and 5 run. The run's rows are read from the attached table itself, not
-- through the model, so this test runs before the model is built.
{{ config(tags=['pub_after_series']) }}
{%- set pub = var('pub_target') %}
{%- set run_id = env_var(pub.run_id_var, '') %}

with series as (
    select station_key from {{ source('pgdt_pub', 'estimated_net_flow') }} where run_id = '{{ run_id }}'
),

staged as (
    select station_key, count(*) as n, count(distinct (month, daytype)) as cells, min(month) as lo, max(month) as hi,
           count(*) filter (where daytype not in ('weekday', 'weekend')) as other
    from {{ ref('stg_pub__station_typical') }}
    group by station_key
)

select 'stg_pub__station_typical: a station of the series has not its 24 rows' as problem, s.station_key
from series as s
left join staged as t on t.station_key = s.station_key
where t.station_key is null or t.n <> 24 or t.cells <> 24 or t.lo <> 1 or t.hi <> 12 or t.other <> 0
union all
select 'stg_pub__station_typical: a station without a series has rows', t.station_key
from staged as t
where t.station_key not in (select station_key from series)
union all
select distinct 'the run''s pub.station_typical holds a station without a series', station_key
from {{ pub.database }}.{{ pub.schema }}.station_typical
where run_id = '{{ run_id }}' and station_key not in (select station_key from series)
