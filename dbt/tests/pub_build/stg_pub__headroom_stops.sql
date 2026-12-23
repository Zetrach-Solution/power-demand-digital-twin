-- The stops of the served headroom that read the run's tables (#1671): one row per problem. The stage raises on every other stop.
--   * a staged station has other than two flag rows, one load and one reverse, or other than one reverse row;
--   * a staged or served duration curve is not the rule's: one two-byte value per hour of the run's fiscal year (dt/publish/headroom.py, float16
--     values; the run's build record's fiscal_year, macros/fiscal_calendar.sql), or none;
--   * the run's pub.station_headroom, pub.headroom_load or pub.headroom_flags holds a row the stage does not. The merge deletes nothing (pub_build_w
--     holds no DELETE on any of them), so a stray would stay, served; the remedy is the run's discard by the Operator (seal_run.py --discard
--     removes the run's headroom first), then the record built again and steps 4 to 6 run.
-- The run's rows are read from the attached tables themselves, not through the models, so this test runs before the models are built.
{{ config(tags=['pub_after_headroom']) }}
{%- set pub = var('pub_target') %}
{%- set run_id = env_var(pub.run_id_var, '') %}
{%- set year_bytes = '2 * ' ~ fiscal_year_hours(pub_run_fiscal_year(pub, run_id)) %}

with staged as (
    select tbl, station_key, coalesce(kind, '') as kind, duration_curve from {{ ref('stg_pub__headroom') }}
),

served as (
    select 'station_headroom' as tbl, station_key, kind, duration_curve from {{ pub.database }}.{{ pub.schema }}.station_headroom where run_id = '{{ run_id }}'
    union all
    select 'headroom_load', station_key, '', duration_curve from {{ pub.database }}.{{ pub.schema }}.headroom_load where run_id = '{{ run_id }}'
    union all
    select 'headroom_flags', station_key, kind, null from {{ pub.database }}.{{ pub.schema }}.headroom_flags where run_id = '{{ run_id }}'
)

select 'stg_pub__headroom: a station has other than one reverse row and two flag rows, one per kind' as problem, station_key
from staged
group by station_key
having count(*) filter (where tbl = 'station_headroom' and kind = 'reverse') <> 1
    or count(*) filter (where tbl = 'headroom_flags') <> 2
    or count(distinct kind) filter (where tbl = 'headroom_flags' and kind in ('load', 'reverse')) <> 2
union all
select 'stg_pub__headroom: a duration curve is not the year''s hours of two-byte values', station_key
from staged
where octet_length(duration_curve) <> {{ year_bytes }}
union all
select 'the run''s pub.' || s.tbl || ' holds a row the stage does not', s.station_key
from served as s
where not exists (select 1 from staged as t where t.tbl = s.tbl and t.station_key = s.station_key and t.kind = s.kind)
union all
select 'the run''s pub.' || tbl || ' holds a duration curve that is not the year''s hours of two-byte values', station_key
from served
where octet_length(duration_curve) <> {{ year_bytes }}
