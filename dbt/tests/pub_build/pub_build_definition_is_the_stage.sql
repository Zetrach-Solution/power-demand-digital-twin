-- What metadata.build_definition records for the run being built is the stages' (#1557, #1580, #1591, #1609, #1671, #1791): one row per definition of
-- the legend scale, the service areas, the member frames, the lenses, the headroom map or the build values that the run does not record, and one per definition it records
-- with another value or unit. The merge never overwrites, so an older value recorded before this build is caught here.
{{ config(tags=['pub_after_headroom']) }}
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}

with served as (
    select name, value, unit from {{ ref('pub_build_definition') }} where run_id = '{{ run_id }}'
),

staged as (
    select name, value, unit from {{ ref('stg_pub__legend_scale') }}
    union all
    select name, value, unit from {{ ref('stg_pub__service_area_definition') }}
    union all
    select name, value, unit from {{ ref('stg_pub__frames_definition') }}
    union all
    select name, value, unit from {{ ref('stg_pub__lens_definition') }}
    union all
    select name, value, unit from {{ ref('stg_pub__headroom_definition') }}
    union all
    select name, value, unit from {{ ref('stg_pub__build_values') }}
)

select 'build_definition: the run does not record the definition' as problem, s.name
from staged as s
where s.name not in (select name from served)
union all
select 'build_definition: the run records another value than the stage', s.name
from staged as s
join served as d on d.name = s.name
where d.value is distinct from s.value or d.unit is distinct from s.unit
