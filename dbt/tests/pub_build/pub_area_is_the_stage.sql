-- What pub.area serves for the run being built is the stage's, no more and no less (#1549): the symmetric difference over the four columns the model
-- writes, one row per differing row, and one row when the run does not hold exactly ten areas.
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}
{%- set columns = ['utility', 'name_en', 'name_ja', 'north_south'] %}

with served as (
    select {{ columns | join(', ') }} from {{ ref('pub_area') }} where run_id = '{{ run_id }}'
),

staged as (
    select {{ columns | join(', ') }} from {{ ref('stg_pub__area') }}
)

select 'pub.area: served, not staged' as problem, utility from (select * from served except select * from staged)
union all
select 'pub.area: staged, not served', utility from (select * from staged except select * from served)
union all
select 'pub.area does not hold ten areas for the run', null
where (select count(*) from served) <> 10
