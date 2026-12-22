-- What pub.frames serves for the run being built is the stage's, no more and no less (#1591): the symmetric difference over the variable, the frame's
-- md5 and the column order, one row per differing variable. The frames (about 105 MB each) are compared by their md5, as the retired loader compared
-- them inside the database.
{{ config(tags=['pub_after_series']) }}
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}
{%- set columns = 'variable, md5(frame) as frame_md5, column_order' %}

with served as (
    select {{ columns }} from {{ ref('pub_frames') }} where run_id = '{{ run_id }}'
),

staged as (
    select {{ columns }} from {{ ref('stg_pub__frames') }}
)

select 'pub.frames: served, not staged' as problem, variable from (select * from served except select * from staged)
union all
select 'pub.frames: staged, not served', variable from (select * from staged except select * from served)
