-- What metadata.build_definition records for the run being built is the stage's (#1557): one row when the run's legend_scale_mw is missing, and one
-- when it differs from the stage in value or unit. The merge never overwrites, so an older value recorded before this build is caught here.
{{ config(tags=['pub_after_series']) }}
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}

with served as (
    select name, value, unit from {{ ref('pub_build_definition') }} where run_id = '{{ run_id }}'
),

staged as (
    select name, value, unit from {{ ref('stg_pub__legend_scale') }}
)

select 'build_definition: the run does not record the definition' as problem, s.name
from staged as s
where s.name not in (select name from served)
union all
select 'build_definition: the run records another value than the stage', s.name
from staged as s
join served as d on d.name = s.name
where d.value is distinct from s.value or d.unit is distinct from s.unit
