-- What pub.product_copy serves for the run being built is the stage's rows, no more and no less (#1483): the symmetric difference over
-- (key, lang, text), one row per differing row.
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}

with served as (
    select key, lang, text from {{ ref('pub_product_copy') }} where run_id = '{{ run_id }}'
),

staged as (
    select key, lang, text from {{ ref('stg_pub__product_copy') }}
),

served_only as (select * from served except select * from staged),

staged_only as (select * from staged except select * from served)

select 'served, not in the files' as problem, * from served_only
union all
select 'in the files, not served', * from staged_only
