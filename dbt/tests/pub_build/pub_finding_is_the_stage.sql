-- What pub.finding and pub_internal.finding serve for the run being built is the stage's, no more and no less (#1605): the symmetric difference over the
-- audience, the key and the body, one row per differing finding, as the retired loader compared the stored jsonb with the rule's bodies. Both sides go
-- through DuckDB's json(), which drops the spacing jsonb prints, and the stage writes each object's keys in jsonb's order, so neither spacing nor key
-- order reads as a difference.
{{ config(tags=['pub_after_series']) }}
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}

with served as (
    select 'member' as audience, key, cast(json(body) as varchar) as body from {{ ref('pub_finding') }} where run_id = '{{ run_id }}'
    union all
    select 'internal', key, cast(json(body) as varchar) from {{ ref('pub_finding_internal') }} where run_id = '{{ run_id }}'
),

staged as (
    select audience, key, cast(json(body) as varchar) as body from {{ ref('stg_pub__finding') }}
)

select 'finding: served, not staged' as problem, audience, key from (select * from served except select * from staged)
union all
select 'finding: staged, not served', audience, key from (select * from staged except select * from served)
