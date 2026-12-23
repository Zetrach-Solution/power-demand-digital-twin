-- The stops of the member frames that read the run's tables (#1591), as the retired loader ran them: one row per problem. The stage raises on every
-- other stop of dt/publish/station_frames.py.
--   * the stage, and the run's pub.frames, hold other variables than exactly net, pv and demand;
--   * a frame's column order is not the run's service areas by frame_col, or its length is not 2 bytes x the hours of the run's fiscal year
--     (its build record's, macros/fiscal_calendar.sql) x n units: the API reads it so.
-- pub.frames is keyed by (run_id, variable) and checked to those three names, so the merge, which deletes nothing, leaves no stray.
{{ config(tags=['pub_after_series']) }}
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}
{%- set year_bytes = '2 * ' ~ fiscal_year_hours(pub_run_fiscal_year(var('pub_target'), run_id)) %}

with want as (
    select s.side, v.variable
    from (values ('stg_pub__frames'), ('pub.frames')) as s (side)
    cross join (values ('net'), ('pv'), ('demand')) as v (variable)
),

units as (
    select list(station_key order by frame_col) as column_order, count(*) as n
    from {{ ref('pub_service_area') }}
    where run_id = '{{ run_id }}'
),

frames as (
    select 'stg_pub__frames' as side, variable, octet_length(frame) as bytes, column_order from {{ ref('stg_pub__frames') }}
    union all
    select 'pub.frames', variable, octet_length(frame), column_order from {{ ref('pub_frames') }} where run_id = '{{ run_id }}'
)

select coalesce(w.side, f.side) || ': the variables are not exactly net, pv and demand' as problem, coalesce(w.variable, f.variable) as variable
from want as w
full join frames as f on f.side = w.side and f.variable = w.variable
where w.variable is null or f.variable is null
union all
select f.side || ': the column order is not the run''s service areas by frame_col, or the length is not 2 x the year''s hours x n', f.variable
from frames as f, units as u
where f.column_order is distinct from u.column_order or f.bytes <> {{ year_bytes }} * u.n
