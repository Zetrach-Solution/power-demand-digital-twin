-- The stops of the hourly series that read the run's tables (#1613): one row per problem. The stage raises on every other stop of
-- dt/publish/station_series.py.
--   * a staged net, gross or pv is not one two-byte value per hour of the run's fiscal year (its build record's, macros/fiscal_calendar.sql);
--   * the run's pub.station_series or pub.station_mean holds a station the stage does not. The merge deletes nothing (pub_build_w holds no DELETE on
--     either), so a stray would stay, served; the remedy is the run's discard by the Operator (seal_run.py --discard removes the run's
--     series and means, with its ranks and typical days first), then the record built again and steps 4 and 5 run.
-- The run's rows are read from the attached tables themselves, not through the models, so this test runs before the models are built.
{%- set pub = var('pub_target') %}
{%- set run_id = env_var(pub.run_id_var, '') %}
{%- set year_bytes = '2 * ' ~ fiscal_year_hours(pub_run_fiscal_year(pub, run_id)) %}

with staged as (
    select station_key, net, gross, pv from {{ ref('stg_pub__station_series') }}
),

served as (
    select 'pub.station_series' as tbl, station_key from {{ pub.database }}.{{ pub.schema }}.station_series where run_id = '{{ run_id }}'
    union all
    select 'pub.station_mean', station_key from {{ pub.database }}.{{ pub.schema }}.station_mean where run_id = '{{ run_id }}'
)

select 'stg_pub__station_series: net, gross or pv is not the year''s hours of two-byte values' as problem, station_key
from staged
where octet_length(net) <> {{ year_bytes }} or octet_length(gross) <> {{ year_bytes }} or octet_length(pv) <> {{ year_bytes }}
union all
select 'the run''s ' || s.tbl || ' holds a station the stage does not', s.station_key
from served as s
where not exists (select 1 from staged as t where t.station_key = s.station_key)
