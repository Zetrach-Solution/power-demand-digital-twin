-- What pub.key_number serves for the run being built is the stage's published rows, no more and no less (#1439): the symmetric difference over
-- (key, value, unit, file_sha256), one row per differing row.
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}

with served as (
    select key, value, unit, file_sha256 from {{ ref('pub_key_number') }} where run_id = '{{ run_id }}'
),

staged as (
    select key, value, unit, file_sha256 from {{ ref('stg_pub__key_number') }} where disclosure = 'published'
),

served_only as (select * from served except select * from staged),

staged_only as (select * from staged except select * from served)

select 'served, not in the file' as problem, * from served_only
union all
select 'in the file, not served', * from staged_only
