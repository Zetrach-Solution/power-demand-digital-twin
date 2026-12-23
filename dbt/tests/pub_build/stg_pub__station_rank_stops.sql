-- The stops of the hourly ranks that read the run's tables (#1598): one row per problem. The stage raises on every other stop of dt/publish/station_rank.py.
--   * a staged set is other than member or strict, or a staged or served rank is not one two-byte value per hour of the run's fiscal year
--     (the run's build record's fiscal_year, macros/fiscal_calendar.sql);
--   * the run's pub.station_rank or pub_internal.station_rank_strict holds a station outside its stage set. The merge deletes nothing (pub_build_w holds
--     no DELETE on either), so a stray would stay, served; the remedy is the run's discard by the Operator (seal_run.py --discard removes
--     the run's ranks with its series), then the record built again and steps 4 and 5 run.
-- The run's rows are read from the attached tables themselves, not through the models, so this test runs before the models are built.
{{ config(tags=['pub_after_series']) }}
{%- set pub = var('pub_target') %}
{%- set run_id = env_var(pub.run_id_var, '') %}
{%- set year_bytes = '2 * ' ~ fiscal_year_hours(pub_run_fiscal_year(pub, run_id)) %}

with staged as (
    select rank_set, station_key, rank from {{ ref('stg_pub__station_rank') }}
),

served as (
    select 'member' as rank_set, station_key, rank from {{ pub.database }}.{{ pub.schema }}.station_rank where run_id = '{{ run_id }}'
    union all
    select 'strict', station_key, rank from {{ pub.database }}.{{ pub.internal_schema }}.station_rank_strict where run_id = '{{ run_id }}'
)

select 'stg_pub__station_rank: the set is not member or strict, or the rank is not the year''s hours of two-byte values' as problem, rank_set, station_key
from staged
where rank_set not in ('member', 'strict') or octet_length(rank) <> {{ year_bytes }}
union all
select 'the run''s ' || s.rank_set || ' ranks hold a station outside the stage''s set', s.rank_set, s.station_key
from served as s
where not exists (select 1 from staged as t where t.rank_set = s.rank_set and t.station_key = s.station_key)
union all
select 'the run''s ' || rank_set || ' ranks hold a rank that is not the year''s hours of two-byte values', rank_set, station_key
from served
where octet_length(rank) <> {{ year_bytes }}
