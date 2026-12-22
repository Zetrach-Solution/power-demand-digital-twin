-- Each frame pub.frames serves for the run being built has the sha256 the run records (#1591): frames_sha256 for net, frames_<variable>_sha256 for pv
-- and demand, the names the API reads (dt/api/store.py). pub_build_definition inserts a definition and never overwrites one, so a frame rebuilt from
-- other series under a hash recorded before is caught here, and the build stops until the run is rolled back and built again. It reads what
-- pub_build_definition records, so it runs with that model in step 6 (tag pub_after_headroom, #1671), after step 5 has served the frames.
{{ config(tags=['pub_after_headroom']) }}
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}

with served as (
    select variable, sha256(frame) as sha
    from {{ ref('pub_frames') }}
    where run_id = '{{ run_id }}'
),

recorded as (
    select name, value
    from {{ ref('pub_build_definition') }}
    where run_id = '{{ run_id }}'
)

select 'pub.frames: the frame''s sha256 is not the one the run records' as problem, s.variable
from served as s
left join recorded as r on r.name = case when s.variable = 'net' then 'frames_sha256' else 'frames_' || s.variable || '_sha256' end
where r.value is distinct from s.sha
