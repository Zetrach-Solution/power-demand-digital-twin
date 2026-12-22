-- What pub.lens_unit and pub.lens_frame serve for the run being built is the stages', no more and no less (#1609): the symmetric difference of each, one
-- row per differing unit or frame. A unit compares over the eleven columns the model writes; its geometry as a JSON value, both sides through DuckDB's
-- json(), which drops the spacing jsonb prints, the stage writing each object's keys in jsonb's order, so neither spacing nor key order reads as a
-- difference. A frame (the municipality frames are about 31 MB each) compares by its md5, as the retired loader compared them inside the database.
{{ config(tags=['pub_after_series']) }}
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}
{%- set units = 'lens, unit_index, unit_key, name_ja, parent, grain, coverage_demand, coverage_pv, centre_lon, centre_lat, cast(json(geometry) as varchar) as geometry' %}
{%- set frames = 'lens, variable, md5(frame) as frame_md5' %}

with served_units as (
    select {{ units }} from {{ ref('pub_lens_unit') }} where run_id = '{{ run_id }}'
),

staged_units as (
    select {{ units }} from {{ ref('stg_pub__lens') }}
),

served_frames as (
    select {{ frames }} from {{ ref('pub_lens_frame') }} where run_id = '{{ run_id }}'
),

staged_frames as (
    select {{ frames }} from {{ ref('stg_pub__lens_frame') }}
)

select 'pub.lens_unit: served, not staged' as problem, lens, cast(unit_index as varchar) as item
from (select * from served_units except select * from staged_units)
union all
select 'pub.lens_unit: staged, not served', lens, cast(unit_index as varchar) from (select * from staged_units except select * from served_units)
union all
select 'pub.lens_frame: served, not staged', lens, variable from (select * from served_frames except select * from staged_frames)
union all
select 'pub.lens_frame: staged, not served', lens, variable from (select * from staged_frames except select * from served_frames)
